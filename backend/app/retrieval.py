"""Search personal data and issue versioned evidence with exact source slices."""

import hashlib
import logging
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable

from pgvector.sqlalchemy import Vector
from sqlalchemy import String, case, cast, delete, func, insert, select, type_coerce

from .data_schema import (
    annotations,
    books,
    passages,
    search_embeddings,
    search_terms,
    topic_annotations,
)

HAN = "\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003134f"
TOKEN = re.compile(rf"[{HAN}]+|[^\W_{HAN}]+", re.UNICODE)
QUESTION_WORDS = re.compile(
    r"为什么|有没有|能不能|什么|如何|哪些|怎么|是否|可以|哪个|这一本|这本|那本"
)
TITLE = re.compile(r"《[^》]{1,100}》")
PERSONAL_RECALL = re.compile(
    r"我.{0,100}(?:印象(?:最|更|很|比较)?深|划过|划线过|标记过|批注过|摘录过|记过|记下过)"
    r"|我的.{0,30}(?:划线|批注|摘录|笔记|感想)"
)
logger = logging.getLogger(__name__)


def terms(text: str) -> Counter:
    result = Counter()
    for match in TOKEN.finditer(text.casefold()):
        word = match.group()
        if re.fullmatch(rf"[{HAN}]+", word):
            result.update(word)
            result.update(word[index : index + 2] for index in range(len(word) - 1))
        else:
            result[word[:128]] += 1
    return result


def _query_terms(query: str) -> list[str]:
    if len(query) == 1:
        return list(terms(query))
    # A shared Han character alone is weak evidence for a multi-character query.
    return [word for word in terms(QUESTION_WORDS.sub(" ", query)) if len(word) > 1][
        :240
    ]


def _title_key(title: str) -> str:
    text = unicodedata.normalize("NFKC", title).casefold()
    return "".join(char for char in text if not char.isspace() and not unicodedata.category(char).startswith("P"))


def _one_title_edit(left: str, right: str) -> bool:
    if min(len(left), len(right)) < 6 or abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right, strict=True)) == 1
    short, long = sorted((left, right), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def _embedding_vector(values: Iterable[float]) -> list[float]:
    vector = [float(item) for item in values]
    if (
        not 1 <= len(vector) <= 4096
        or any(not math.isfinite(x) for x in vector)
        or not any(vector)
    ):
        raise ValueError(
            "Embedding must be a finite, nonzero vector of at most 4096 dimensions"
        )
    return vector


def _cosine(left, right):
    if len(left) != len(right):
        return -1.0
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    return (
        sum(a * b for a, b in zip(left, right, strict=True)) / (left_norm * right_norm)
        if left_norm and right_norm
        else -1.0
    )


def _display_quote(row, kind):
    text = row["text"]
    if kind == "annotation" and row.get("source_note"):
        return f"{text}\n{row['source_note']}"
    return text


def _version(row, kind):
    return f"{row['edition_id']}:1" if kind == "passage" else str(row["version"])


def _evidence(row, kind):
    source = _display_quote(row, kind)
    quote = source[:4000]
    content_hash = hashlib.sha256(quote.encode()).hexdigest()
    annotation = kind == "annotation"
    passage_id = row["passage_id"] if annotation else row["id"]
    # The citation spans are over the evidence's own source text. A highlight's
    # separately verified book range is represented by `anchor`.
    return {
        "evidence_id": f"{kind}:{row['id']}:{_version(row, kind)}",
        "source_kind": "annotation" if annotation else "book_text",
        "source_id": row["id"],
        "source_version": _version(row, kind),
        "book_id": row["book_id"],
        "edition_id": row["edition_id"],
        "chapter": row.get("chapter"),
        "passage_id": passage_id,
        "locator": {"paragraph_id": row["id"], "start": 0, "end": len(quote)},
        "anchor": row.get("segments") or [],
        "quote": quote,
        "speaker_kind": "user" if annotation and row["kind"] == "note" else "unknown",
        "reader_relation": ["highlighted"]
        if annotation and row["kind"] == "highlight"
        else [],
        "alignment_status": row["alignment_status"] if annotation else "exact",
        "content_hash": content_hash,
        "read_event_id": None,
        "truncated": len(quote) < len(source),
        **(
            {
                "annotation_id": row["id"],
                "annotation_kind": row["kind"],
                "provider": row["provider"],
            }
            if annotation
            else {}
        ),
    }


class Retrieval:
    @staticmethod
    def is_book_recall(query):
        return len(TITLE.findall(query)) == 1 and bool(PERSONAL_RECALL.search(query))

    def resolve_named_book(self, owner_id, query):
        titles = TITLE.findall(query)
        if len(titles) != 1:
            return None

        target = _title_key(titles[0])
        if not target:
            return None
        with self.engine.connect() as conn:
            catalog = [(row.id, _title_key(row.title)) for row in conn.execute(
                select(books.c.id, books.c.title).where(books.c.owner_id == owner_id)
            )]
        exact = [book_id for book_id, key in catalog if key == target]
        if exact:
            return exact[0] if len(exact) == 1 else None
        if len(target) < 3:
            return None
        candidates = [book_id for book_id, key in catalog if target in key or _one_title_edit(target, key)]
        return candidates[0] if len(candidates) == 1 else None

    def book_annotations(self, owner_id, book_id, limit=20):
        with self.engine.connect() as conn:
            rows = conn.execute(select(annotations).where(
                annotations.c.owner_id == owner_id,
                annotations.c.book_id == book_id,
                annotations.c.deleted.is_(False),
                annotations.c.excluded.is_(False),
            ).order_by(annotations.c.created_at.desc(), annotations.c.id)
                .limit(max(1, min(50, limit)))).mappings()
            return [_evidence(row, "annotation") for row in rows]

    @staticmethod
    def _reindex(conn, owner_id, kind, document_id, text):
        conn.execute(
            delete(search_terms).where(
                search_terms.c.owner_id == owner_id,
                search_terms.c.kind == kind,
                search_terms.c.document_id == document_id,
            )
        )
        conn.execute(
            delete(search_embeddings).where(
                search_embeddings.c.owner_id == owner_id,
                search_embeddings.c.kind == kind,
                search_embeddings.c.document_id == document_id,
            )
        )
        if text and (tokens := terms(text)):
            conn.execute(
                insert(search_terms),
                [
                    {
                        "owner_id": owner_id,
                        "kind": kind,
                        "document_id": document_id,
                        "term": token,
                        "frequency": min(count, 100),
                    }
                    for token, count in tokens.items()
                ],
            )

    def _index_annotation(self, conn, owner_id, row):
        content = (
            None
            if row["excluded"] or row["deleted"]
            else _display_quote(row, "annotation")
        )
        self._reindex(conn, owner_id, "annotation", row["id"], content)

    @staticmethod
    def _visible_rows(conn, owner_id, kind, ids, book_id=None):
        if not ids:
            return []
        table = annotations if kind == "annotation" else passages
        where = [table.c.owner_id == owner_id, table.c.id.in_(ids)]
        if book_id:
            where.append(table.c.book_id == book_id)
        if kind == "annotation":
            where.extend([table.c.excluded.is_(False), table.c.deleted.is_(False)])
        return list(conn.execute(select(table).where(*where)).mappings())

    def index_embeddings(self, owner_id: str, *, limit: int = 200) -> int:
        """Index current visible material through a configured, versioned embedding adapter."""
        if not self.embedding or not self.embedding_version:
            return 0
        pending = []
        with self.engine.connect() as conn:
            for kind, table in (("annotation", annotations), ("passage", passages)):
                known = select(search_embeddings.c.document_id).where(
                    search_embeddings.c.owner_id == owner_id,
                    search_embeddings.c.kind == kind,
                    search_embeddings.c.embedding_version == self.embedding_version,
                )
                ids = list(
                    conn.execute(
                        select(table.c.id)
                        .where(
                            table.c.owner_id == owner_id,
                            table.c.id.not_in(known),
                            *(
                                [
                                    table.c.excluded.is_(False),
                                    table.c.deleted.is_(False),
                                ]
                                if kind == "annotation"
                                else []
                            ),
                        )
                        .order_by(table.c.id)
                        .limit(limit)
                    ).scalars()
                )
                pending.extend(
                    (kind, row) for row in self._visible_rows(conn, owner_id, kind, ids)
                )
                if len(pending) >= limit:
                    break
        saved = 0
        for kind, row in pending[:limit]:
            vector = _embedding_vector(self.embedding(_display_quote(row, kind)))
            with self._write(owner_id) as conn:
                now = self._visible_rows(conn, owner_id, kind, [row["id"]])
                if not now or _version(now[0], kind) != _version(row, kind):
                    continue
                key = [
                    search_embeddings.c.owner_id == owner_id,
                    search_embeddings.c.kind == kind,
                    search_embeddings.c.document_id == row["id"],
                    search_embeddings.c.embedding_version == self.embedding_version,
                ]
                if conn.execute(
                    select(search_embeddings.c.document_id).where(*key)
                ).first():
                    continue
                conn.execute(
                    insert(search_embeddings).values(
                        owner_id=owner_id,
                        kind=kind,
                        document_id=row["id"],
                        embedding_version=self.embedding_version,
                        source_version=_version(row, kind),
                        embedding=vector,
                    )
                )
                saved += 1
        return saved

    def _vector_ranking(self, conn, owner_id, kind, table, filters, vector, limit):
        embeddings = search_embeddings.c
        version = (
            cast(table.c.version, String)
            if kind == "annotation"
            else table.c.edition_id + ":1"
        )
        scope = (
            embeddings.owner_id == owner_id,
            embeddings.kind == kind,
            embeddings.embedding_version == self.embedding_version,
            embeddings.source_version == version,
            *filters,
        )
        join = search_embeddings.join(table, table.c.id == embeddings.document_id)
        if conn.dialect.name == "postgresql":
            pgvector = type_coerce(embeddings.embedding, Vector())
            # Rolling migrations can leave vectors of different dimensions in
            # a table. Guard the distance expression itself before ordering.
            distance = case(
                (
                    func.vector_dims(pgvector) == len(vector),
                    pgvector.cosine_distance(vector),
                )
            )
            matches = conn.execute(
                select(embeddings.document_id, distance.label("distance"))
                .select_from(join)
                .where(*scope, distance < 1)
                .order_by("distance", embeddings.document_id)
                .limit(limit)
            ).all()
            return [(document_id, 1 - value) for document_id, value in matches]

        vectors = conn.execute(
            select(embeddings.document_id, embeddings.embedding)
            .select_from(join)
            .where(*scope)
        )
        neighbors = (
            (document_id, _cosine(vector, saved)) for document_id, saved in vectors
        )
        return sorted(
            (item for item in neighbors if item[1] > 0),
            key=lambda item: (-item[1], item[0]),
        )[:limit]

    def search(
        self, owner_id, query, limit=10, topic_id=None, *, kind=None, book_id=None
    ):
        query = query.strip()[:1000]
        limit = max(1, min(limit, 50))
        if kind not in {None, "annotation", "passage"} or not query:
            return []
        book_id = book_id or self.resolve_named_book(owner_id, query)
        if self.is_book_recall(query):
            return self.book_annotations(owner_id, book_id, limit) if book_id and kind != "passage" else []
        if book_id:
            query = TITLE.sub(" ", query).strip()
        tokens = _query_terms(query)
        named_titles = set(TITLE.findall(query.casefold()))
        min_matches = 2 if len(tokens) > 3 else 1
        kinds = [kind] if kind else ["annotation", "passage"]
        query_vector = None
        if self.embedding and self.embedding_version:
            try:
                query_vector = _embedding_vector(self.embedding(query))
            except (ImportError, OSError, RuntimeError, TypeError, ValueError) as error:
                logger.warning(
                    "embedding search fell back to keywords (%s)", type(error).__name__
                )
        with self.engine.connect() as conn:
            candidates = {}
            in_topic = set()
            if topic_id:
                in_topic = set(
                    conn.execute(
                        select(topic_annotations.c.annotation_id).where(
                            topic_annotations.c.owner_id == owner_id,
                            topic_annotations.c.topic_id == topic_id,
                        )
                    ).scalars()
                )
            for doc_kind in kinds:
                table = annotations if doc_kind == "annotation" else passages
                filters = [table.c.owner_id == owner_id]
                if book_id:
                    filters.append(table.c.book_id == book_id)
                if doc_kind == "annotation":
                    filters.extend(
                        [table.c.deleted.is_(False), table.c.excluded.is_(False)]
                    )
                rank_sources = []
                if tokens:
                    term_weight = func.length(search_terms.c.term)
                    score = func.sum(
                        term_weight * term_weight + 0.05 * search_terms.c.frequency
                    ).label("score")
                    matches = func.count().label("match_count")
                    ranks = list(
                        conn.execute(
                            select(search_terms.c.document_id, score, matches)
                            .select_from(
                                search_terms.join(
                                    table, table.c.id == search_terms.c.document_id
                                ),
                            )
                            .where(
                                search_terms.c.owner_id == owner_id,
                                search_terms.c.kind == doc_kind,
                                search_terms.c.term.in_(tokens),
                                *filters,
                            )
                            .group_by(search_terms.c.document_id)
                            .having(matches >= (1 if named_titles else min_matches))
                            .order_by(score.desc(), search_terms.c.document_id)
                            .limit(limit * 6)
                        ).mappings()
                    )
                    pending = {row["document_id"]: row for row in ranks}
                    visible = self._visible_rows(
                        conn, owner_id, doc_kind, list(pending), book_id
                    )
                    lexical = {}
                    for row in visible:
                        rank = pending[row["id"]]
                        quote = _display_quote(row, doc_kind).casefold()
                        exact = query.casefold() in quote
                        named = any(title in quote for title in named_titles)
                        if rank["match_count"] >= min_matches or named or exact:
                            lexical[row["id"]] = float(rank["score"]) + (
                                12 if exact or named else 0
                            )
                    rank_sources.append(
                        sorted(lexical.items(), key=lambda item: (-item[1], item[0]))
                    )
                if query_vector is not None:
                    rank_sources.append(
                        self._vector_ranking(
                            conn,
                            owner_id,
                            doc_kind,
                            table,
                            filters,
                            query_vector,
                            limit * 6,
                        )
                    )
                fusion = {}
                for ranking in rank_sources:
                    for position, (document_id, _) in enumerate(ranking, start=1):
                        fusion[document_id] = fusion.get(document_id, 0.0) + 1 / (
                            60 + position
                        )
                for row in self._visible_rows(
                    conn, owner_id, doc_kind, list(fusion), book_id
                ):
                    score = fusion[row["id"]] + (0.002 if row["id"] in in_topic else 0)
                    if doc_kind == "annotation":
                        score += 0.001
                    candidates[row["id"]] = (score, _evidence(row, doc_kind))
            ranked = sorted(
                candidates.values(), key=lambda item: (-item[0], item[1]["source_id"])
            )
            result = []
            seen = set()
            for score, row in ranked:
                key = (row["passage_id"], row["quote"])
                if key in seen:
                    continue
                seen.add(key)
                result.append({**row, "score": score})
                if len(result) >= limit:
                    break
            return result

    def read_context(self, owner_id, passage_id, radius=1):
        radius = max(0, min(radius, 4))
        with self.engine.connect() as conn:
            matches = self._visible_rows(conn, owner_id, "passage", [passage_id])
            if not matches:
                return []
            source = matches[0]
            rows = conn.execute(
                select(passages)
                .where(
                    passages.c.owner_id == owner_id,
                    passages.c.edition_id == source["edition_id"],
                    passages.c.chapter == source["chapter"],
                    passages.c.ordinal.between(
                        source["ordinal"] - radius, source["ordinal"] + radius
                    ),
                )
                .order_by(passages.c.ordinal)
            ).mappings()
            return [_evidence(row, "passage") for row in rows]

    def resolve_evidence(self, owner_id, ref):
        """Resolve an immutable reference against the current visible source."""
        source_kind = ref.get("source_kind")
        if source_kind not in {"annotation", "book_text"}:
            return None
        kind = "annotation" if source_kind == "annotation" else "passage"
        with self.engine.connect() as conn:
            rows = self._visible_rows(conn, owner_id, kind, [ref.get("source_id")])
            if not rows:
                return None
            current = _evidence(rows[0], kind)
        if all(
            ref.get(key) == current[key]
            for key in ("source_version", "content_hash", "evidence_id")
        ):
            return current
        return None

    def validate_evidence(self, owner_id, evidence):
        current = self.resolve_evidence(owner_id, evidence)
        return current is not None and all(
            evidence.get(key) == current[key]
            for key in ("quote", "locator", "passage_id", "edition_id", "book_id")
        )
