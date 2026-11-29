"""Owner-scoped data routes for the local reading workspace."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .ingestion import MAX_UPLOAD_BYTES
from .store import DataError, DataStore

router = APIRouter(prefix="/api")


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImportRecord(Body):
    source_id: str = Field(min_length=1, max_length=512)
    book_id: str | None = Field(default=None, max_length=36)
    edition_id: str | None = Field(default=None, max_length=36)
    text: str = Field(min_length=1, max_length=12000)
    kind: Literal["highlight", "note"] = "highlight"
    chapter: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=12000)
    source_metadata: dict | None = None


class ImportBody(Body):
    provider: str = Field(min_length=1, max_length=64)
    records: list[ImportRecord] = Field(max_length=1500)


class AnnotationBody(Body):
    kind: Literal["highlight", "note"]
    text: str | None = Field(default=None, max_length=12000)
    passage_id: str | None = Field(default=None, max_length=128)
    start: int | None = Field(default=None, ge=0, strict=True)
    end: int | None = Field(default=None, ge=0, strict=True)
    operation_id: str = Field(min_length=1, max_length=160)
    topic_id: str | None = Field(default=None, max_length=36)


class ChangeBody(Body):
    excluded: bool | None = None
    text: str | None = Field(default=None, max_length=12000)
    expected_version: int | None = Field(default=None, ge=1)


class TopicBody(Body):
    title: str = Field(min_length=1, max_length=500)


def _context(request: Request) -> tuple[DataStore, str]:
    return request.app.state.store, request.app.state.settings.owner_id


Context = Annotated[tuple[DataStore, str], Depends(_context)]


def _call(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except DataError as exc:
        raise HTTPException(exc.status_code, str(exc)) from None


@router.get("/books")
def books(context: Context):
    store, owner = context
    return _call(store.list_books, owner)


@router.post("/books/import", status_code=201)
async def import_book(
    request: Request,
    context: Context,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
    title: Annotated[str | None, Query(max_length=500)] = None,
    author: Annotated[str | None, Query(max_length=500)] = None,
):
    store, owner = context
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "Book upload exceeds the upload limit")
        body.extend(chunk)
    return await run_in_threadpool(
        _call, store.import_book, owner, filename, bytes(body), title, author
    )


@router.get("/books/{book_id}/passages")
def book_passages(book_id: str, context: Context, edition_id: str | None = None):
    store, owner = context
    return _call(store.list_passages, owner, book_id, edition_id)


@router.get("/annotations")
def annotations(
    context: Context,
    q: Annotated[str | None, Query(max_length=500)] = None,
    book_id: str | None = None,
    trash: bool = False,
    order: Literal["asc", "desc"] = "desc",
):
    store, owner = context
    return _call(store.list_annotations, owner, q, book_id, trash, order)


@router.post("/annotations/import")
def import_annotations(body: ImportBody, context: Context):
    store, owner = context
    return _call(
        store.import_annotations,
        owner,
        body.provider,
        [record.model_dump() for record in body.records],
    )


@router.post("/annotations", status_code=201)
def save_annotation(body: AnnotationBody, context: Context):
    store, owner = context
    return _call(store.create_annotation, owner, **body.model_dump())


@router.patch("/annotations/{annotation_id}")
def change_annotation(annotation_id: str, body: ChangeBody, context: Context):
    store, owner = context
    return _call(store.change_annotation, owner, annotation_id, **body.model_dump())


@router.delete("/annotations/{annotation_id}")
def delete_annotation(annotation_id: str, context: Context, permanent: bool = False):
    store, owner = context
    return _call(store.delete_annotation, owner, annotation_id, permanent)


@router.post("/annotations/{annotation_id}/restore")
def restore_annotation(annotation_id: str, context: Context):
    store, owner = context
    return _call(store.change_annotation, owner, annotation_id, deleted=False)


@router.get("/topics")
def list_topics(context: Context):
    store, owner = context
    return _call(store.list_topics, owner)


@router.post("/topics", status_code=201)
def create_topic(body: TopicBody, context: Context):
    store, owner = context
    return _call(store.create_topic, owner, body.title)


@router.get("/topics/{topic_id}")
def get_topic(topic_id: str, context: Context):
    store, owner = context
    return _call(store.get_topic, owner, topic_id)


@router.delete("/topics/{topic_id}", status_code=204)
def delete_topic(topic_id: str, context: Context):
    store, owner = context
    _call(store.delete_topic, owner, topic_id)


@router.post("/topics/{topic_id}/annotations/{annotation_id}")
def link_annotation(topic_id: str, annotation_id: str, context: Context):
    store, owner = context
    return _call(store.link_to_topic, owner, annotation_id, topic_id)


@router.get("/export")
def export(context: Context):
    store, owner = context
    return JSONResponse(
        _call(store.export, owner),
        headers={
            "Content-Disposition": 'attachment; filename="reading-export.json"',
            "Cache-Control": "no-store",
        },
    )
