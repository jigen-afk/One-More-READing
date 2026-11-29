import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Thread
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import make_url
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .agent import SAVE, Review, RunStopped, SkillRegistry, make_result
from .data_api import router as data_router
from .embedding import LocalEmbedding
from .intent import JevIntent, choose_route
from .providers import ChatModel, ProviderError, WeRead
from .public_search import PublicSearch
from .run_store import TERMINAL, RunConflict, RunStore
from .settings import ROOT, Settings
from .store import DataError, DataStore

logger = logging.getLogger(__name__)
LOCAL_HOSTS = ["localhost", "127.0.0.1", "[::1]", "testserver"]


class RunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=6500)
    topic_id: str | None = Field(default=None, max_length=128)
    mode: Literal["search", "rag", "agent"] | None = None
    scope: Literal["personal", "expanded", "free"] | None = None
    user_event_id: str = Field(min_length=1, max_length=128)
    public_keywords: str | None = Field(default=None, max_length=120)


class Continuation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    answer: str = Field(min_length=1, max_length=2000)
    user_event_id: str = Field(min_length=1, max_length=128)


def snapshot(row, store):
    result = row["result"]
    outcome = row["outcome"]
    if result and any(not store.validate_evidence(row["owner_id"], item)
                      for item in result.get("evidence", [])):
        result = make_result(limitation="来源已更新或不可用，请重新回顾。")
        outcome = "partial"
    return {
        "id": row["id"], "topic_id": row["topic_id"], "status": row["status"],
        "revision": row["revision"], "created": row["created"], "outcome": outcome,
        "question": row["request"]["input"]["question"],
        "scope": row["request"]["input"]["scope"], "mode": row["request"]["input"]["mode"],
        "clarification": row["clarification"], "result": result,
    }


def run_worker(stop, runtime, store, model, weread, skills, public_search=None):
    while not stop.is_set():
        try:
            row = runtime.claim()
        except Exception as error:  # noqa: BLE001 -- keep polling other runs after a repository failure
            logger.warning("run claim failed (%s)", type(error).__name__)
            stop.wait(1)
            continue
        if row is None:
            stop.wait(0.12)
            continue
        try:
            history = []
            if row["topic_id"]:
                previous = runtime.list(row["owner_id"], row["topic_id"])
                history = [
                    {"question": item["request"]["input"]["question"][:600],
                     "clarification_answer": (item["continuation"] or {}).get("answer")}
                    for item in previous if item["id"] != row["id"] and item["status"] == "completed"
                ][:5][::-1]
            execution = Review(row, store, runtime, model, weread, skills, history, public_search=public_search)
            result, clarification = execution.run()
            if clarification:
                runtime.finish(row, status="waiting_user", clarification=clarification, trace=execution.trace)
                continue
            if result["receipt"] or result["answer"]:
                outcome = "success" if not result["limitation"] else "partial"
            elif result["evidence"] or result["external_material"]:
                outcome = "partial" if result["limitation"] else "success"
            else:
                outcome = "insufficient_evidence"
            runtime.finish(row, status="completed", result=result, outcome=outcome, trace=execution.trace,
                           evidence_is_valid=store.validate_evidence)
        except RunStopped:
            continue
        except Exception as error:  # noqa: BLE001 -- contain failures from one execution
            logger.warning("run %s failed (%s)", row["id"], type(error).__name__)
            try:
                runtime.finish(row, status="failed",
                               result=make_result(limitation="回顾运行出错，未确认的写入请在笔记列表核对。"),
                               trace=[{"kind": "error", "type": type(error).__name__}])
            except Exception as finish_error:  # noqa: BLE001 -- a failed lease can later be claimed again
                logger.warning("run finalization failed (%s)", type(finish_error).__name__)


def index_worker(stop, store, owner):
    while not stop.is_set():
        try:
            count = store.index_embeddings(owner, limit=16)
        except Exception as error:  # noqa: BLE001 -- index adapter failures leave keyword search usable
            logger.warning("embedding index paused (%s)", type(error).__name__)
            stop.wait(30)
        else:
            stop.wait(0.2 if count else 2)


def create_app(settings: Settings | None = None, *, model=None, weread=None, embedding=None,
               public_search=None, classifier=None):
    settings = settings or Settings.from_env()
    if model is None and settings.model_api_key and settings.model_base_url and settings.model_name:
        model = ChatModel(settings)
    if weread is None and settings.weread_api_key:
        weread = WeRead(settings.weread_api_key)
    if public_search is None and settings.public_web_search:
        public_search = PublicSearch(settings.brave_search_api_key)
    if classifier is None and settings.typesafe_api_key:
        classifier = JevIntent(settings.typesafe_api_key, settings.jev_model)
    if settings.embedding_model_path and embedding is None:
        if not settings.embedding_version:
            raise ValueError("EMBEDDING_VERSION is required when using a local embedding model.")
        embedding = LocalEmbedding(settings.embedding_model_path)
    if embedding is not None and not settings.embedding_version:
        raise ValueError("Set the version of the embedding adapter.")
    skills = SkillRegistry()

    @asynccontextmanager
    async def lifespan(app):
        url = make_url(settings.database_url)
        if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
            Path(url.database).parent.mkdir(parents=True, exist_ok=True)
        store = DataStore(settings.database_url, embedding=embedding,
                          embedding_version=settings.embedding_version or None)
        store.initialize()
        runtime = RunStore(store.engine, store._write)
        runtime.initialize()
        store.on_annotation_change = runtime.invalidate
        store.on_topic_delete = runtime.delete_topic_history
        app.state.store = store
        app.state.runtime = runtime
        stop = Event()
        worker = Thread(target=run_worker, args=(stop, runtime, store, model, weread, skills, public_search),
                        name="reading-run-worker", daemon=True)
        worker.start()
        indexer = None
        if embedding is not None:
            indexer = Thread(target=index_worker, args=(stop, store, settings.owner_id),
                             name="reading-index-worker", daemon=True)
            indexer.start()
        try:
            yield
        finally:
            stop.set()
            await run_in_threadpool(worker.join, 65)
            if indexer:
                await run_in_threadpool(indexer.join, 10)
            store.close()

    app = FastAPI(title="Reading Agent", lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)

    @app.exception_handler(DataError)
    async def handle_data_error(_request, error):
        return JSONResponse({"detail": str(error)}, status_code=error.status_code)

    @app.middleware("http")
    async def local_writes(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and request.method not in {"GET", "HEAD", "OPTIONS"}:
            parsed = urlsplit(origin)
            if parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1", "testserver"}:
                return Response("Invalid local origin", status_code=403)
        return await call_next(request)

    app.include_router(data_router)
    owner = settings.owner_id

    def fetch(run_id):
        row = app.state.runtime.get(owner, run_id)
        if row is None:
            raise HTTPException(404, "找不到回顾任务。")
        return row

    @app.get("/api/health")
    def health():
        return {"status": "ok", "model_configured": model is not None, "weread_configured": weread is not None,
                "external_configured": public_search is not None or (weread is not None and settings.external_search),
                "jev_configured": classifier is not None,
                "embedding_configured": embedding is not None}

    @app.post("/api/runs", status_code=202)
    def create_run(body: RunInput):
        if not body.question.strip():
            raise HTTPException(422, "请输入问题。")
        event_input = body.model_dump()
        request = event_input.copy()
        intent = "legacy"
        if body.mode is None and body.scope is None and body.public_keywords is None:
            mode, scope, keywords, intent = choose_route(
                body.question, model_available=model is not None, classifier=classifier,
                save_requested=bool(SAVE.fullmatch(body.question.strip())),
            )
            request.update(mode=mode, scope=scope, public_keywords=keywords)
        else:
            request.update(mode=body.mode or "agent", scope=body.scope or "personal")
        if request["mode"] == "agent" and not settings.agent_loop:
            request["mode"] = "rag"
        versioned_config = {"skills": skills.versions() if settings.skill_loading else {},
                            "model": settings.model_name, "external_search": settings.external_search,
                            "intent": intent,
                            "embedding_version": settings.embedding_version or None}
        try:
            row = app.state.runtime.create(owner, request, versioned_config, app.state.store.require_topic,
                                           event_input=event_input)
        except RunConflict as error:
            raise HTTPException(409, str(error)) from None
        if row is None:
            raise HTTPException(404, "议题已删除。")
        return snapshot(row, app.state.store)

    @app.get("/api/runs")
    def list_runs(topic_id: str | None = None):
        return [snapshot(row, app.state.store) for row in app.state.runtime.list(owner, topic_id)]

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        return snapshot(fetch(run_id), app.state.store)

    @app.get("/api/runs/{run_id}/trace")
    def get_trace(run_id: str):
        row = fetch(run_id)
        return {"run_id": run_id, "config": row["request"]["config"], "events": row["trace"] or []}

    @app.post("/api/runs/{run_id}/cancel")
    def cancel_run(run_id: str):
        fetch(run_id)
        return snapshot(app.state.runtime.cancel(owner, run_id) or fetch(run_id), app.state.store)

    @app.post("/api/runs/{run_id}/resume")
    def resume_run(run_id: str, body: Continuation):
        fetch(run_id)
        if not body.answer.strip():
            raise HTTPException(422, "请输入补充信息。")
        try:
            row = app.state.runtime.resume(owner, run_id, body.revision, body.user_event_id, body.answer)
        except RunConflict as error:
            raise HTTPException(409, str(error)) from None
        return snapshot(row or fetch(run_id), app.state.store)

    @app.get("/api/runs/{run_id}/events")
    async def events(run_id: str, request: Request, last_event_id: str | None = Header(default=None)):
        await run_in_threadpool(fetch, run_id)

        async def stream():
            previous = last_event_id
            for tick in range(400):
                if await request.is_disconnected():
                    return
                row = await run_in_threadpool(app.state.runtime.get, owner, run_id)
                if row is None:
                    return
                value = await run_in_threadpool(snapshot, row, app.state.store)
                revision = str(value["revision"])
                if previous != revision:
                    yield f"id: {revision}\nevent: run\ndata: {json.dumps(value, ensure_ascii=False)}\n\n"
                    previous = revision
                if row["status"] in TERMINAL | {"waiting_user"}:
                    return
                if tick % 40 == 0:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.2)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post("/api/integrations/weread/sync")
    def sync():
        if weread is None:
            raise HTTPException(503, detail={"code": "not_configured", "message": "微信读书尚未配置。"})
        store = app.state.store
        totals = {"status": "ok", "books": 0, "created": 0, "updated": 0, "unchanged": 0, "skipped": 0}
        try:
            for remote_id, info, records in weread.notebooks():
                book = store.ensure_source_book(owner, "weread", remote_id,
                                                info.get("title") or f"微信读书 {remote_id}",
                                                info.get("author") or "")
                for record in records:
                    record["book_id"] = book["id"]
                if records:
                    stats = store.import_annotations(owner, "weread", records)
                    for key in ("created", "updated", "unchanged", "skipped"):
                        totals[key] += stats[key]
                totals["books"] += 1
        except ProviderError as error:
            code = 429 if error.code == "rate_limited" else 502
            raise HTTPException(code, detail={"code": error.code, "message": error.detail,
                                              "progress": totals}) from None
        return totals

    dist = ROOT / "apps" / "web" / "dist"
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    return app


app = create_app()
